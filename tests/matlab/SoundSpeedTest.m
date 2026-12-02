classdef SoundSpeedTest < matlab.unittest.TestCase
% Tests that VSX and EchoFrame use one speed of sound.
%
% Run from the repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('SoundSpeedTest')"

    methods (Test)
        function agreeingCopiesPass(testCase)
            testCase.verifyWarningFree(@() effusive.echoframe.assertSoundSpeedConsistent( ...
                testCase.resource(1540), struct('c0', 1540), struct('c0', single(1540))));
        end

        function singlePrecisionOfTheReconstructionCopyIsAccepted(testCase)
            effusive.echoframe.assertSoundSpeedConsistent( ...
                testCase.resource(1540.37), struct('c0', 1540.37), struct('c0', single(1540.37)));
        end

        function aTransmitModelWithAnotherSpeedIsRejected(testCase)
            testCase.verifyError(@() effusive.echoframe.assertSoundSpeedConsistent( ...
                testCase.resource(1540), struct('c0', 1510), struct('c0', single(1540))), ...
                'effusive:soundSpeedMismatch');
        end

        function aReconstructionWithAnotherSpeedIsRejectedAndNamed(testCase)
            try
                effusive.echoframe.assertSoundSpeedConsistent( ...
                    testCase.resource(1540), struct('c0', 1540), struct('c0', single(1480)));
                testCase.verifyFail('Expected an error.');
            catch ME
                testCase.verifyEqual(ME.identifier, 'effusive:soundSpeedMismatch');
                testCase.verifySubstring(ME.message, 'ReconSpec.c0');
            end
        end
    end

    methods (Access = private)
        function Resource = resource(~, speed)
            Resource = struct('Parameters', struct('speedOfSound', speed));
        end
    end
end
