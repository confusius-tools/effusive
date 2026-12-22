function ReconSpec = prepareFourierBeamforming(ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec)
% Build Fourier beamforming lookup tables for EchoFrame reconstruction.
%
% Parameters
% ----------
% ProbeSpec : struct
%     EchoFrame probe specification.
% TransmitSpec : struct
%     EchoFrame transmit specification.
% ReceiveSpec : struct
%     EchoFrame receive specification.
% ReconSpec : struct
%     EchoFrame reconstruction specification.
%
% Returns
% -------
% ReconSpec : struct
%     Reconstruction specification with Fourier lookup fields populated.

% SPDX-License-Identifier: LGPL-3.0-or-later
% Adapted and modified from EchoFrame (https://github.com/BrainEchoLab/EchoFrame),
% echoframe/matlab/core/imaging/echoframe_setup_fourier.m.
% Copyright (c) 2022-2026 EchoFrame Contributors. Unlike the rest of Effusive,
% this file is under the GNU Lesser General Public License, version 3 or
% later: see LICENSES/LGPL-3.0-or-later.txt.

    switch ReceiveSpec.sampling_mode
        case 'BS50BW'
            nZ = single(ReceiveSpec.nSamples * round(4 / ReceiveSpec.samples_per_wavelength));
            dZ = ReconSpec.c0 / ReceiveSpec.Fs_base;
            frequencyAxis = fftshift(-0.5:1 / nZ:0.5 - 1 / nZ) * ReceiveSpec.Fs_base;
        case 'BS67BW'
            nZ = single(ReceiveSpec.nSamples * 2);
            dZ = ReconSpec.c0 / (ReceiveSpec.Fs_base * 2);
            frequencyAxis = fftshift(-0.5:1 / nZ:0.5 - 1 / nZ) * ReceiveSpec.Fs_base * 2;
        case 'BS100BW'
            nZ = single(ReceiveSpec.nSamples * round(4 / ReceiveSpec.samples_per_wavelength));
            dZ = ReconSpec.c0 / ReceiveSpec.Fs_base;
            frequencyAxis = fftshift(-0.5:1 / nZ:0.5 - 1 / nZ) * ReceiveSpec.Fs_base;
        case 'NS200BW'
            nZ = single(ReceiveSpec.nSamples * round(4 / ReceiveSpec.samples_per_wavelength));
            dZ = ReconSpec.c0 / ReceiveSpec.Fs_base;
            frequencyAxis = fftshift(-0.5:1 / nZ:0.5 - 1 / nZ) * ReceiveSpec.Fs_base;
        otherwise
            error('Unsupported sampling mode: %s.', ReceiveSpec.sampling_mode);
    end

    switch ReconSpec.nDims
        case 2
            nX = single(ReceiveSpec.nChannels);
            dX = single(ProbeSpec.pitchX);
            kxVector = (-0.5:1 / nX:0.5 - 1 / nX) * 2 * pi / dX;
            kzVector = (-0.5:1 / nZ:0.5 - 1 / nZ) * 4 * pi / dZ;
            maxK = max(abs([kxVector kzVector]));
            kxVector = single(fftshift(kxVector ./ maxK));
            kzVector = single(fftshift(kzVector ./ maxK));
        otherwise
            error('Unsupported ReconSpec.nDims: %d.', ReconSpec.nDims);
    end
    gamma = 2 / nZ;

    switch ReceiveSpec.sampling_mode
        case 'BS50BW'
            lowerBound = ceil(nZ / 4 - nZ / 16) + 1;
            upperBound = floor(nZ / 4 + nZ / 16);
            kzVector = fftshift(kzVector(lowerBound:upperBound));
            frequencyAxis = fftshift(frequencyAxis(lowerBound:upperBound));
            freqMapping = fftshift(1:nZ / 8);
        case 'BS67BW'
            % The negative-frequency half starts after the positive half in FFT order.
            lowerBound = nZ / 2 + 1;
            upperBound = lowerBound + nZ / 4 - 1;
            kzVector = fftshift(kzVector(lowerBound:upperBound));
            frequencyAxis = frequencyAxis(lowerBound:upperBound);
            freqMapping = 1:nZ / 4;
        case 'BS100BW'
            lowerBound = ceil(nZ / 4 - nZ / 8) + 1;
            upperBound = floor(nZ / 4 + nZ / 8);
            kzVector = fftshift(kzVector(lowerBound:upperBound));
            frequencyAxis = fftshift(frequencyAxis(lowerBound:upperBound));
            freqMapping = fftshift(1:nZ / 4);
        case 'NS200BW'
            lowerBound = 1;
            upperBound = nZ / 2;
            kzVector = fftshift(kzVector(lowerBound:upperBound));
            frequencyAxis = frequencyAxis(lowerBound:upperBound);
            freqMapping = 1:nZ / 2;
    end

    switch ReconSpec.nDims
        case 2
            [kZ, kX] = ndgrid(kzVector, kxVector);
            spectrumWeighting = tukeywin(length(kzVector), 0.2) * tukeywin(length(kxVector), 0.2)';
            spectrumWeighting = fftshift(spectrumWeighting);
    end

    switch ReconSpec.nDims
        case 2
            delayIndices = ones(length(kzVector), length(kxVector), ReceiveSpec.nTransmissions, 'single');
            weights = ones(length(kzVector), length(kxVector), ReceiveSpec.nTransmissions, 'single');
            for iTransmission = 1:ReceiveSpec.nTransmissions
                theta = TransmitSpec.steerX(iTransmission);
                k = (kZ.^2 + kX.^2) ./ (2 * kZ * cosd(theta) + 2 * kX * sind(theta));
                mask = abs(k) < abs(kZ) * 2;
                k = (k * 2) .* mask;
                k(isnan(k(:))) = 0;
                kOffset = floor(k ./ gamma - 1 / 2);
                kk = mod(kOffset + 1, nZ) + 1;
                indices = kk - lowerBound + 1;
                arg = (k ./ gamma - floor(k ./ gamma - 1 / 2));
                phaseWeights = exp(-1i * pi .* arg);
                spectrumWeightingNew = ((kZ * 2 * cosd(theta)) .* (kX * sind(theta))) < 0.01;
                phaseWeights = phaseWeights .* (spectrumWeighting .* spectrumWeightingNew);
                phaseWeights(isnan(phaseWeights(:))) = 0;
                indices(isnan(indices(:))) = 0;
                badHigh = indices(:) > ReceiveSpec.nSamplesIQ;
                badLow = indices(:) < 1;
                indices(badHigh) = 1;
                indices(badLow) = 1;
                indices = freqMapping(indices);
                delayIndices(:, :, iTransmission) = indices;
                weights(:, :, iTransmission) = phaseWeights;
            end
    end

    scaling = single(ReceiveSpec.nTransmissions * ReconSpec.nz * ReconSpec.nx * 2);
    ReconSpec.delayIndices = int32(delayIndices - 1);
    ReconSpec.interpolationWeights = single(weights ./ scaling);
    ReconSpec.frequencyAxis = single(frequencyAxis);

    transmitDelays = TransmitSpec.transmitDelays(:, 1, :) * 2 * pi;
    active = find(TransmitSpec.apodization);
    if numel(active) < 2
        % No plane wave to fit: use every element, so the delays stay finite
        % (BrainEchoLab/EchoFrame#43).
        active = 1:size(transmitDelays, 1);
    end
    delayAx = median(diff(transmitDelays(active, :)));
    middleElementReal = floor(ProbeSpec.nElementsX / 2);
    middleElementRf = floor(ReceiveSpec.nChannels / 2);
    delayB = transmitDelays(middleElementReal, :) - double(middleElementRf) * delayAx;
    ReconSpec.planewaveDelays = single([delayAx' delayB']);
end
